/* Offline reproductions of the observed refinement trail and SPA loading race.
   No browser credentials, history or remote network requests are used. */
const fs = require('fs'),
  vm = require('vm'),
  assert = require('node:assert/strict'),
  path = require('path');
const root = process.argv[2] || path.join(__dirname, '../browser-extension');
const adapter = fs.readFileSync(path.join(root, 'adapter.js'), 'utf8');
const background = fs.readFileSync(path.join(root, 'background.js'), 'utf8');
const origin = 'https://www.webofscience.com';
const summary = origin + '/wos/woscc/summary/search-id/relevance/1';
function element(value = '', extra = {}) {
  return {
    nodeType: 1,
    innerText: value,
    style: { visibility: 'visible', display: 'block', opacity: '1' },
    getClientRects: () => [{}],
    getAttribute: () => null,
    querySelector: () => null,
    querySelectorAll: () => [],
    cloneNode() {
      let icon = true;
      return {
        get textContent() {
          return value + (icon ? ' keyboard_arrow_right' : '');
        },
        querySelectorAll: () => [
          {
            remove() {
              icon = false;
            }
          }
        ]
      };
    },
    ...extra
  };
}
async function adapterChecks() {
  let query = 'translation',
    applied = 'translation',
    clicked = 0,
    zero = false,
    loading = false,
    hasRows = true,
    breadcrumbs = true;
  const input = element('', {
    value: query,
    focus() {},
    dispatchEvent() {},
    closest: () => null
  });
  const button = element('Search', {
    click() {
      clicked++;
    }
  });
  const link = element('Example paper', {
    href: origin + '/wos/woscc/full-record/WOS:1'
  });
  const row = element('Example paper', {
    querySelector: (s) => (s.includes('title-link') ? link : null)
  });
  const hidden = element('Refine results for unrelated', {
    style: { visibility: 'hidden' }
  });
  const ctx = {
    URL,
    location: {
      href: summary,
      hostname: 'www.webofscience.com',
      pathname: new URL(summary).pathname
    },
    innerWidth: 1200,
    innerHeight: 800,
    getComputedStyle: (e) => e.style,
    clearTimeout,
    setTimeout: (fn) => setTimeout(fn, 0),
    Event: class {},
    HTMLInputElement: {
      prototype: Object.defineProperty({}, 'value', {
        set(v) {
          this.value = v;
        }
      })
    },
    document: {
      title: 'WoS',
      querySelector: (s) => (s === '#snNextPageTop' ? { value: '1' } : null),
      querySelectorAll(s) {
        const selectors = {
          '.cdx-breadcrumb__list-item': [
            element('Smart Search'),
            element('Results for rhetoric'),
            element('Refine results for literary translation'),
            element('Refine results for ' + applied),
            hidden
          ],
          '.summary-record': hasRows ? [row] : [],
          '#composeQuerySmartSearch,[data-ta="search-criteria-input"]': [input],
          'button[data-ta="run-search"]': [button],
          '[aria-busy="true"],.loading-mask,mat-progress-bar': loading
            ? [element()]
            : [],
          'main,[role="main"],.no-results,.no-records': zero
            ? [element('No results found.')]
            : []
        };
        return s === '.cdx-breadcrumb__list-item' && !breadcrumbs
          ? []
          : selectors[s] || [];
      }
    }
  };
  vm.createContext(ctx);
  vm.runInContext(adapter, ctx);
  const snap = () => ctx.researchPage('snapshot');
  assert.equal((await snap()).query, 'translation');
  // Typing a new query does not mean the returned records have changed.
  input.value = 'other query';
  assert.equal((await snap()).query, 'translation');
  assert.equal(
    (await ctx.researchPage('search', { query: ' TRANSLATION ' }))
      .reuse_results,
    true
  );
  assert.equal(clicked, 0);
  assert.equal(
    (await ctx.researchPage('search', { query: 'new topic' })).acted,
    true
  );
  assert.equal(clicked, 1);
  assert.equal(input.value, 'new topic');
  applied = 'rhetoric (Topic)';
  assert.equal(
    (await ctx.researchPage('snapshot', { query: 'rhetoric' })).query_matches,
    true
  );
  assert.equal(
    (await ctx.researchPage('search', { query: 'rhetoric' })).reuse_results,
    true
  );
  assert.equal((await snap()).query, 'rhetoric (Topic)');
  for (const field of ['Title', 'All Fields', 'Author', 'Publication Name']) {
    applied = 'rhetoric (' + field + ')';
    assert.equal(
      (await ctx.researchPage('snapshot', { query: 'rhetoric' })).query_matches,
      true
    );
  }
  applied = 'rhetoric (practice)';
  assert.equal(
    (await ctx.researchPage('snapshot', { query: 'rhetoric' })).query_matches,
    false
  );
  applied = '"rhetoric" (Topic)';
  assert.equal(
    (await ctx.researchPage('snapshot', { query: 'rhetoric' })).query_matches,
    false
  );
  assert.equal(
    (await ctx.researchPage('snapshot', { query: '"rhetoric"' })).query_matches,
    true
  );
  applied = 'rhetoric AND translation (Topic)';
  assert.equal(
    (await ctx.researchPage('snapshot', { query: 'rhetoric' })).query_matches,
    false
  );
  assert.equal(
    (await ctx.researchPage('snapshot', { query: 'rhetoric AND translation' }))
      .query_matches,
    true
  );
  applied = '"literary translation" AND rhetoric';
  assert.equal((await snap()).query, applied);
  assert.equal(
    (
      await ctx.researchPage('search', {
        query: 'literary translation AND rhetoric'
      })
    ).reuse_results,
    undefined
  );
  applied = 'keyboard_arrow_right';
  assert.equal((await snap()).query, 'keyboard_arrow_right');
  // New UI: title is the committed query; editing the input is not a search.
  breadcrumbs = false;
  ctx.document.title = 'rhetoric – 58,872 – Web of Science Core Collection';
  input.value = 'translation';
  assert.equal((await snap()).query, 'rhetoric');
  button.disabled = true;
  assert.equal(
    (await ctx.researchPage('search', { query: 'rhetoric' })).reuse_results,
    true
  );
  assert.equal(
    (await ctx.researchPage('snapshot', { query: 'translation' }))
      .query_matches,
    false
  );
  button.disabled = false;
  assert.equal(
    (await ctx.researchPage('search', { query: 'translation' })).acted,
    true
  );
  assert.equal((await snap()).query, 'rhetoric');
  ctx.document.title = 'translation – 120 – Web of Science Core Collection';
  assert.equal(
    (await ctx.researchPage('snapshot', { query: 'translation' }))
      .query_matches,
    true
  );
  ctx.document.title = 'Web of Science';
  assert.equal((await snap()).query, null);
  breadcrumbs = true;
  hasRows = false;
  assert.equal((await snap()).kind, 'navigation');
  button.disabled = true;
  const oldClicks = clicked;
  assert.equal(
    (await ctx.researchPage('search', { query: applied })).await_results,
    true
  );
  assert.equal(clicked, oldClicks); // Same pending query is never resubmitted.
  let validationTicks = 0;
  ctx.setTimeout = (fn) =>
    setTimeout(() => {
      if (++validationTicks === 3) button.disabled = false;
      fn();
    }, 0);
  assert.equal(
    (await ctx.researchPage('search', { query: 'new validation query' })).acted,
    true
  );
  assert.equal(clicked, oldClicks + 1);
  assert.ok(validationTicks >= 3);
  zero = true;
  assert.equal((await snap()).no_results, true);
  assert.equal((await snap()).kind, 'results');
  loading = true;
  assert.equal((await snap()).no_results, false);
}
function event() {
  return {
    handlers: [],
    addListener(f) {
      this.handlers.push(f);
    }
  };
}
async function transportChecks() {
  let handler,
    n = 0;
  const calls = [],
    messages = [],
    tabs = new Map([[33, { id: 33, windowId: 7, url: summary }]]);
  const windowState = { state: 'minimized', focused: false };
  const port = {
    onMessage: event(),
    onDisconnect: event(),
    postMessage: (m) => messages.push(m)
  };
  const chrome = {
    storage: {
      session: {
        get: async () => ({}),
        set: async () => {},
        remove: async () => {}
      },
      local: {
        get: async () => ({}),
        set: async () => {},
        remove: async () => {}
      }
    },
    runtime: {
      id: 'test',
      onMessage: event(),
      onStartup: event(),
      connectNative: () => port
    },
    action: { setBadgeText() {} },
    alarms: { create: async () => {}, clear: async () => {}, onAlarm: event() },
    permissions: { onRemoved: event(), contains: async () => true },
    tabs: {
      query: async () => Array.from(tabs.values()),
      onCreated: event(),
      onRemoved: event(),
      onUpdated: event(),
      get: async (id) => tabs.get(id),
      create: async (args) => {
        tabs.set(99, { id: 99, windowId: 7, ...args });
        return tabs.get(99);
      },
      update: async (id, args) => Object.assign(tabs.get(id), args)
    },
    windows: {
      get: async () => windowState,
      update: async (id, args) => {
        assert.equal(id, 7);
        return Object.assign(windowState, args);
      }
    },
    scripting: {
      executeScript: async ({ target, args }) => {
        calls.push({ target: target.tabId, action: args[0] });
        return [{ result: await handler(target.tabId, ...args) }];
      }
    }
  };
  const ctx = {
    chrome,
    URL,
    Map,
    Set,
    Promise,
    navigator: { userAgent: 'Chrome' },
    clearTimeout,
    setTimeout: (fn) => setTimeout(fn, 0),
    importScripts() {},
    researchPage() {}
  };
  vm.createContext(ctx);
  vm.runInContext(background, ctx);
  await vm.runInContext('ready', ctx);
  await new Promise((resolve) =>
    chrome.runtime.onMessage.handlers[0](
      { type: 'connect', tab: 33 },
      { id: 'test' },
      resolve
    )
  );
  const result = (query = 'translation', url = summary) => ({
    url,
    kind: 'results',
    query,
    page: 1,
    loading: false,
    candidates: [
      { title: 'Shared paper', url: origin + '/wos/woscc/full-record/WOS:1' }
    ]
  });
  const shell = (url) => ({
    url,
    kind: 'navigation',
    candidates: [],
    links: [{ text: 'Help', url: origin + '/help' }],
    loading: false
  });
  const command = (action, extra = {}) => ({
    id: action + '-' + Date.now(),
    tab_id: 33,
    action,
    generation: vm.runInContext('epoch', ctx),
    ...extra
  });
  // Old breadcrumb -> shell -> new result, including identical first record.
  n = 0;
  handler = () =>
    ++n <= 5 ? result('rhetoric') : n <= 10 ? shell(summary) : result();
  assert.equal(
    (
      await ctx.settle(
        command('search', { query: 'translation' }),
        ctx.signature(result('rhetoric')),
        true
      )
    ).query,
    'translation'
  );
  assert.ok(n >= 13);
  handler = (tab, action, args) => {
    assert.equal(action, 'snapshot');
    assert.equal(args.query, 'rhetoric');
    return { ...result('rhetoric (Topic)'), query_matches: true };
  };
  assert.equal(
    (
      await ctx.settle(
        command('search', { query: 'rhetoric' }),
        'previous',
        true
      )
    ).query,
    'rhetoric (Topic)'
  );
  // Loading an exact URL must not accept a previous record or a navigation shell.
  const target = origin + '/wos/woscc/summary/new-search/relevance/1';
  tabs.set(99, { id: 99, windowId: 7, url: target, status: 'complete' });
  n = 0;
  handler = () =>
    ++n <= 5
      ? result()
      : n <= 10
        ? shell(target)
        : result('translation', target);
  assert.equal(
    (await ctx.settle(command('open', { url: target }), '', false, 99)).url,
    target
  );
  assert.ok(n >= 13);
  // Result URLs use the companion tab for lazy rows and retain the search tab.
  n = 0;
  calls.length = 0;
  handler = (tab, action, args) => {
    assert.equal(tab, 99);
    // Wait through a navigation shell without bringing the reader forward.
    assert.equal(tabs.get(tab).active, false);
    if (action === 'materialize_results')
      return args.offset >= 4 ? { done: true } : { ready: true };
    if (++n <= 5) return shell(target);
    return {
      ...result('translation', target),
      candidates: Array.from({ length: 4 }, (_, i) => ({
        title: 'Paper ' + i,
        url: origin + '/wos/woscc/full-record/WOS:' + i
      }))
    };
  };
  const open = command('open', { url: target });
  await ctx.run(open);
  assert.equal(
    messages.find((m) => m.id === open.id).result.candidates.length,
    4
  );
  assert.equal(tabs.get(33).url, summary);
  assert.ok(
    calls.some((c) => c.target === 99 && c.action === 'materialize_results')
  );
  // Reproduce the real use case: Zotero foreground, WoS hidden/minimized.
  tabs.get(33).active = false;
  Object.assign(windowState, { state: 'minimized', focused: false });
  n = 0;
  handler = (tab, action) => {
    assert.equal(tab, 33);
    assert.equal(tabs.get(tab).active, false);
    assert.equal(windowState.focused, false);
    assert.equal(windowState.state, 'minimized');
    if (action === 'search_entry') return { ready: true };
    if (action === 'search') return { await_results: true };
    if (action === 'materialize_results') return { done: true };
    return ++n <= 5 ? shell(summary) : result();
  };
  const hidden = command('search', { query: 'translation' });
  await ctx.run(hidden);
  assert.equal(
    messages.find((m) => m.id === hidden.id).result.candidates.length,
    1
  );
  const basic = origin + '/wos/woscc/basic-search';
  n = 0;
  handler = () => ({ ...shell(basic), search_ready: ++n > 5 });
  assert.equal(
    (await ctx.settle(command('open', { url: basic }), '', false, 99))
      .search_ready,
    true
  );
  assert.ok(n > 5); // Opening a search entry must wait for its actual input.
  // Fresh CNKI pages may add a language query and already show result rows.
  const cnki = 'https://kns.cnki.net/kns8s/search';
  n = 0;
  handler = () => ({
    url: cnki + '?language=CHS',
    kind: 'results',
    candidates: [],
    search_ready: ++n > 5
  });
  assert.ok((await ctx.settle(command('entry', { url: cnki }))).search_ready);
  assert.ok(n > 5);
  // Explicit zero results count; an empty shell or stale query never does.
  handler = () => ({ ...result(), candidates: [], no_results: true });
  assert.equal(
    (
      await ctx.settle(
        command('search', { query: 'translation' }),
        'previous',
        true
      )
    ).no_results,
    true
  );
  handler = () => shell(target);
  await assert.rejects(
    ctx.settle(command('open', { url: target }), '', false, 99),
    /检索结果尚未载入/
  );
  handler = () => result('rhetoric');
  await assert.rejects(
    ctx.settle(command('search', { query: 'translation' }), 'previous', true),
    /旧检索/
  );
  // A result list cannot be accepted as an article and a user challenge is surfaced.
  handler = () => result();
  await assert.rejects(
    ctx.settle(
      command('open', { url: origin + '/wos/woscc/full-record/WOS:2' })
    ),
    /详情尚未载入/
  );
  handler = () => ({ status: 'needs_user', message: 'Verify' });
  assert.equal(
    (await ctx.settle(command('search', { query: 'translation' }))).status,
    'needs_user'
  );
  // No mixing if the user navigates while this page's lazy rows are read.
  handler = (tab, action) =>
    action === 'materialize_results'
      ? { ready: true }
      : result('another topic');
  await assert.rejects(
    ctx.collectResults(command('search'), result()),
    /发生变化/
  );
  // Next page may legitimately contain the same first record: page is identity.
  handler = () => ({ ...result(), page: 2 });
  assert.equal(
    (await ctx.settle(command('next'), ctx.signature(result()), true)).page,
    2
  );
}
(async () => {
  await adapterChecks();
  await transportChecks();
  console.log(
    'PASS: applied refinement query, icons, edited input, repeat/change search, Boolean query, delayed shell, result URL, companion lazy rows, zero hits, stale results, challenge, changed page, pagination'
  );
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
